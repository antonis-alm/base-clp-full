from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from almanak.framework.teardown import TeardownMode

from strategy import BaseClpFullStrategy


def _make_strategy(**overrides) -> BaseClpFullStrategy:
    config = {
        "chain": "base",
        "protocol": "uniswap_v3",
        "pool": "WETH/USDC/500",
        "base_token": "WETH",
        "quote_token": "USDC",
        "range_half_width_pct": "0.003",
        "rebalance_tolerance_pct": "0.02",
        "swap_half_excess_fraction": "0.5",
        "swap_max_slippage": "0.005",
        "weth_reserve": "0.0001",
        "usdc_reserve": "0.10",
        "min_total_deploy_usd": "25",
        "force_action": "",
        "force_swap_usd": "25",
        "force_position_id": None,
    }
    config.update(overrides)
    return BaseClpFullStrategy(config=config, chain="base", wallet_address="0x" + "1" * 40)


def _make_market(*, pool_price: Decimal, weth: Decimal, usdc: Decimal):
    market = SimpleNamespace()
    market.pool_price_by_pair = lambda *args, **kwargs: SimpleNamespace(price=pool_price)

    def balance(token: str):
        if token == "WETH":
            return SimpleNamespace(balance=weth, balance_usd=weth * pool_price)
        if token == "USDC":
            return SimpleNamespace(balance=usdc, balance_usd=usdc)
        raise ValueError("unknown token")

    market.balance = balance
    return market


def test_open_lp_centered_plus_minus_point_three_percent_when_balanced():
    strategy = _make_strategy()
    market = _make_market(pool_price=Decimal("3000"), weth=Decimal("1"), usdc=Decimal("3000"))

    intent = strategy.decide(market)

    assert intent.intent_type.value == "LP_OPEN"
    assert intent.pool == "WETH/USDC/500"
    assert intent.protocol == "uniswap_v3"
    assert intent.range_lower == Decimal("2991")
    assert intent.range_upper == Decimal("3009")


def test_lp_open_uses_full_deployable_balances_minus_reserves():
    strategy = _make_strategy(weth_reserve="0.01", usdc_reserve="5")
    market = _make_market(pool_price=Decimal("3000"), weth=Decimal("1"), usdc=Decimal("3000"))

    intent = strategy.decide(market)

    assert intent.intent_type.value == "LP_OPEN"
    assert intent.amount0 == Decimal("0.99")
    assert intent.amount1 == Decimal("2995")


def test_pre_open_imbalance_swaps_half_excess_weth_to_usdc():
    strategy = _make_strategy(weth_reserve="0", usdc_reserve="0")
    market = _make_market(pool_price=Decimal("3000"), weth=Decimal("1"), usdc=Decimal("100"))

    intent = strategy.decide(market)

    assert intent.intent_type.value == "SWAP"
    assert intent.from_token == "WETH"
    assert intent.to_token == "USDC"
    assert intent.amount_usd == Decimal("1450")


def test_pre_open_imbalance_swaps_half_excess_usdc_to_weth():
    strategy = _make_strategy(weth_reserve="0", usdc_reserve="0")
    market = _make_market(pool_price=Decimal("3000"), weth=Decimal("0.1"), usdc=Decimal("3000"))

    intent = strategy.decide(market)

    assert intent.intent_type.value == "SWAP"
    assert intent.from_token == "USDC"
    assert intent.to_token == "WETH"
    assert intent.amount_usd == Decimal("1350")


def test_holds_single_position_while_price_inside_active_range():
    strategy = _make_strategy()
    strategy._position_id = "123"
    strategy._active_lower = Decimal("2991")
    strategy._active_upper = Decimal("3009")
    market = _make_market(pool_price=Decimal("3000"), weth=Decimal("0.5"), usdc=Decimal("1500"))

    intent = strategy.decide(market)

    assert intent.intent_type.value == "HOLD"


def test_closes_position_when_price_exits_active_range():
    strategy = _make_strategy()
    strategy._position_id = "123"
    strategy._active_lower = Decimal("2991")
    strategy._active_upper = Decimal("3009")
    market = _make_market(pool_price=Decimal("3015"), weth=Decimal("0.5"), usdc=Decimal("1500"))

    intent = strategy.decide(market)

    assert intent.intent_type.value == "LP_CLOSE"
    assert intent.position_id == "123"


def test_reopens_on_subsequent_loop_after_close_callback():
    strategy = _make_strategy(weth_reserve="0", usdc_reserve="0")
    strategy._position_id = "123"
    strategy._active_lower = Decimal("2991")
    strategy._active_upper = Decimal("3009")

    close_market = _make_market(pool_price=Decimal("3015"), weth=Decimal("0.5"), usdc=Decimal("1500"))
    close_intent = strategy.decide(close_market)
    strategy.on_intent_executed(close_intent, success=True, result=SimpleNamespace())

    reopen_market = _make_market(pool_price=Decimal("3010"), weth=Decimal("0.5"), usdc=Decimal("1505"))
    reopen_intent = strategy.decide(reopen_market)

    assert reopen_intent.intent_type.value == "LP_OPEN"
    assert reopen_intent.range_lower == Decimal("3000.970")
    assert reopen_intent.range_upper == Decimal("3019.030")


def test_force_action_open_and_close_paths():
    open_strategy = _make_strategy(force_action="open", weth_reserve="0", usdc_reserve="0")
    market = _make_market(pool_price=Decimal("3000"), weth=Decimal("1"), usdc=Decimal("3000"))

    open_intent = open_strategy.decide(market)
    assert open_intent.intent_type.value == "LP_OPEN"

    close_strategy = _make_strategy(force_action="close", force_position_id="999")
    close_intent = close_strategy.decide(market)
    assert close_intent.intent_type.value == "LP_CLOSE"
    assert close_intent.position_id == "999"


def test_teardown_returns_only_lp_close_when_position_exists():
    strategy = _make_strategy()
    strategy._position_id = "321"

    intents = strategy.generate_teardown_intents(mode=TeardownMode.SOFT)

    assert len(intents) == 1
    assert intents[0].intent_type.value == "LP_CLOSE"
    assert intents[0].position_id == "321"
