from __future__ import annotations

from unittest.mock import patch

from dashboard.ui import _format_fee_tier, render_custom_dashboard


def test_dashboard_module_imports():
    assert callable(render_custom_dashboard)


def test_format_fee_tier_from_bps():
    assert _format_fee_tier("500") == "0.05%"
    assert _format_fee_tier(3000) == "0.30%"


def test_render_custom_dashboard_uses_uniswap_template_config():
    strategy_config = {
        "pool": "WETH/USDC/500",
        "protocol": "uniswap_v3",
        "chain": "base",
    }
    session_state = {"existing": "value"}
    api_client = object()

    config = object()
    prepared_state = {"prepared": True}

    with (
        patch("dashboard.ui.get_uniswap_v3_config", return_value=config) as mock_get_config,
        patch("dashboard.ui.prepare_lp_session_state", return_value=prepared_state) as mock_prepare,
        patch("dashboard.ui.render_lp_dashboard") as mock_render,
    ):
        render_custom_dashboard("dep-1", strategy_config, api_client, session_state)

    mock_get_config.assert_called_once_with(
        token0="WETH",
        token1="USDC",
        fee_tier="0.05%",
        chain="base",
    )
    mock_prepare.assert_called_once_with(
        api_client,
        session_state=session_state,
        config=config,
    )
    mock_render.assert_called_once_with(
        "dep-1",
        strategy_config,
        prepared_state,
        config,
        api_client=api_client,
    )
