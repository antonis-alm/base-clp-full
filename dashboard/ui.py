from __future__ import annotations

from typing import Any

try:
    from almanak.framework.dashboard.templates import (
        get_uniswap_v3_config,
        prepare_lp_session_state,
        render_lp_dashboard,
    )
except ModuleNotFoundError as exc:
    if exc.name != "streamlit":
        raise

    def _missing_streamlit(*args, **kwargs):
        raise ModuleNotFoundError(
            "streamlit is required for dashboard rendering. "
            "Install streamlit to use dashboard UI features."
        )

    get_uniswap_v3_config = _missing_streamlit
    prepare_lp_session_state = _missing_streamlit
    render_lp_dashboard = _missing_streamlit

_FEE_BPS_TO_PCT = {
    "100": "0.01%",
    "500": "0.05%",
    "3000": "0.30%",
    "10000": "1.00%",
}


def _format_fee_tier(value: Any) -> str:
    if isinstance(value, str) and value.endswith("%"):
        return value
    try:
        return _FEE_BPS_TO_PCT.get(str(int(value)), f"{int(value) / 10000:.2f}%")
    except (TypeError, ValueError):
        return "0.30%"


def _parse_pool(pool: str, default_fee_tier: str) -> tuple[str, str, str]:
    parts = [part.strip() for part in pool.split("/") if part.strip()]
    if len(parts) >= 3:
        return parts[0], parts[1], _format_fee_tier(parts[2])
    if len(parts) == 2:
        return parts[0], parts[1], default_fee_tier
    return "WETH", "USDC", default_fee_tier


def render_custom_dashboard(
    deployment_id: str,
    strategy_config: dict[str, Any],
    api_client: Any,
    session_state: dict[str, Any],
) -> None:
    default_fee_tier = _format_fee_tier(strategy_config.get("fee_tier", 3000))
    token0, token1, fee_tier = _parse_pool(
        str(strategy_config.get("pool", "WETH/USDC/500")),
        default_fee_tier,
    )

    config = get_uniswap_v3_config(
        token0=token0,
        token1=token1,
        fee_tier=fee_tier,
        chain=str(strategy_config.get("chain", "base")),
    )

    prepared_session_state = prepare_lp_session_state(
        api_client,
        session_state=session_state,
        config=config,
    )

    render_lp_dashboard(
        deployment_id,
        strategy_config,
        prepared_session_state,
        config,
        api_client=api_client,
    )
