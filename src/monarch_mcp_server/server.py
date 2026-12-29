"""Backward-compatibility shim.

All tools have been moved to ``monarch_mcp_server.tools.*``.
This module re-exports every public name so that existing imports
(``from monarch_mcp_server.server import get_accounts``) and the
``mcp run`` entry point keep working.
"""

# Re-export core objects
from monarch_mcp_server.app import mcp, main, app  # noqa: F401
from monarch_mcp_server.client import get_monarch_client  # noqa: F401

# Re-export all tool functions
from monarch_mcp_server.tools.auth import (  # noqa: F401
    setup_authentication,
    check_auth_status,
    debug_session_loading,
    monarch_login,
    monarch_login_with_token,
    monarch_logout,
)
from monarch_mcp_server.tools.accounts import (  # noqa: F401
    get_accounts,
    refresh_accounts,
    get_account_holdings,
    get_account_balance_history,
    upload_account_balance_history,
)
from monarch_mcp_server.tools.transactions import (  # noqa: F401
    get_transactions,
    search_transactions,
    get_transaction_details,
    create_transaction,
    update_transaction,
    categorize_transaction,
    update_transaction_notes,
    mark_transaction_reviewed,
    bulk_categorize_transactions,
    delete_transaction,
    get_recurring_transactions,
    get_transactions_needing_review,
)
from monarch_mcp_server.tools.summaries import (  # noqa: F401
    get_transactions_summary,
    get_spending_summary,
)
from monarch_mcp_server.tools.splits import (  # noqa: F401
    get_transaction_splits,
    split_transaction,
)
from monarch_mcp_server.tools.tags import (  # noqa: F401
    get_transaction_tags,
    set_transaction_tags,
    add_transaction_tag,
    create_transaction_tag,
)
from monarch_mcp_server.tools.rules import (  # noqa: F401
    get_transaction_rules,
    create_transaction_rule,
    update_transaction_rule,
    delete_transaction_rule,
)
from monarch_mcp_server.tools.categories import (  # noqa: F401
    get_transaction_categories,
    get_transaction_category_groups,
    create_transaction_category,
    update_category,
    get_category_details,
    get_cashflow_by_month,
)
from monarch_mcp_server.tools.budgets import (  # noqa: F401
    get_budgets,
    set_budget_amount,
)
from monarch_mcp_server.tools.flexible_budget import (  # noqa: F401
    get_flexible_budget,
    set_flexible_budget,
)
from monarch_mcp_server.tools.financial import (  # noqa: F401
    get_cashflow,
    get_net_worth,
    get_net_worth_by_account_type,
)
from monarch_mcp_server.tools.merchants import (  # noqa: F401
    get_merchant,
    update_merchant,
    review_recurring_stream,
)

from monarch_mcp_server.tools.goals import (  # noqa: F401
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

from monarch_mcp_server.tools.goal_link import (  # noqa: F401
    link_transaction_to_savings_goal,
    unlink_transaction_from_savings_goal,
    create_goal_account_allocation,
    update_goal_account_allocation,
    delete_goal_account_allocation,
)


if __name__ == "__main__":
    main()
