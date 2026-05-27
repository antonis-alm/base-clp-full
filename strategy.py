"""Base CLP full-deployment strategy for Uniswap V3 on Base."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from almanak.framework.intents import Intent
from almanak.framework.market import MarketSnapshot
from almanak.framework.market.errors import PoolPriceUnavailableError, PriceUnavailableError
from almanak.framework.strategies import IntentStrategy, almanak_strategy
from almanak.framework.teardown import PositionInfo, PositionType, TeardownMode, TeardownPositionSummary

logger = logging.getLogger(__name__)


@almanak_strategy(
    name="base_clp_full",
    description="Single-position CLP rotation on Base Uniswap V3 WETH/USDC 0.05%.",
    version="1.0.0",
    author="Almanak",
    tags=["lp", "uniswap_v3", "base"],
    supported_chains=["base"],
    supported_protocols=["uniswap_v3"],
    intent_types=["SWAP", "LP_OPEN", "LP_CLOSE", "HOLD"],
    default_chain="base",
)
class BaseClpFullStrategy(IntentStrategy):
    """Single active LP with close/recenter/reopen lifecycle."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        def get_config(key: str, default: Any) -> Any:
            if isinstance(self.config, dict):
                return self.config.get(key, default)
            return getattr(self.config, key, default)

        self.target_chain = str(get_config("chain", self.chain or "base"))
        self.protocol = str(get_config("protocol", "uniswap_v3"))
        self.pool = str(get_config("pool", "WETH/USDC/500"))
        self.base_token = str(get_config("base_token", "WETH"))
        self.quote_token = str(get_config("quote_token", "USDC"))

        self.range_half_width_pct = Decimal(str(get_config("range_half_width_pct", "0.003")))
        self.rebalance_tolerance_pct = Decimal(str(get_config("rebalance_tolerance_pct", "0.02")))
        self.swap_half_excess_fraction = Decimal(str(get_config("swap_half_excess_fraction", "0.5")))
        self.swap_max_slippage = Decimal(str(get_config("swap_max_slippage", "0.005")))

        self.weth_reserve = Decimal(str(get_config("weth_reserve", "0.0001")))
        self.usdc_reserve = Decimal(str(get_config("usdc_reserve", "0.10")))
        self.min_total_deploy_usd = Decimal(str(get_config("min_total_deploy_usd", "25")))

        self.force_action = str(get_config("force_action", "") or "").lower()
        self.force_swap_usd = Decimal(str(get_config("force_swap_usd", "25")))
        self.force_position_id = get_config("force_position_id", None)

        self._position_id: str | None = None
        self._active_lower: Decimal | None = None
        self._active_upper: Decimal | None = None
        self._pending_reopen = False

    def decide(self, market: MarketSnapshot):
        if self.force_action:
            return self._forced_intent(market)

        try:
            pool_price = self._get_pool_price(market)
            weth_bal = market.balance(self.base_token)
            usdc_bal = market.balance(self.quote_token)
        except (PoolPriceUnavailableError, PriceUnavailableError, ValueError) as exc:
            return Intent.hold(reason=f"Market data unavailable: {exc}")

        if self._position_id is not None:
            if self._price_in_active_range(pool_price):
                return Intent.hold(reason=f"Position {self._position_id} in range")
            self._pending_reopen = True
            return Intent.lp_close(
                position_id=self._position_id,
                pool=self.pool,
                collect_fees=True,
                protocol=self.protocol,
                chain=self.target_chain,
            )

        deploy_weth = max(Decimal(str(weth_bal.balance)) - self.weth_reserve, Decimal("0"))
        deploy_usdc = max(Decimal(str(usdc_bal.balance)) - self.usdc_reserve, Decimal("0"))

        deploy_weth_usd = deploy_weth * pool_price
        deploy_usdc_usd = deploy_usdc
        total_usd = deploy_weth_usd + deploy_usdc_usd

        if total_usd < self.min_total_deploy_usd:
            return Intent.hold(reason="Insufficient deployable capital")

        swap_intent = self._build_balancing_swap(deploy_weth_usd, deploy_usdc_usd)
        if swap_intent is not None:
            return swap_intent

        lower = pool_price * (Decimal("1") - self.range_half_width_pct)
        upper = pool_price * (Decimal("1") + self.range_half_width_pct)
        return Intent.lp_open(
            pool=self.pool,
            amount0=deploy_weth,
            amount1=deploy_usdc,
            range_lower=lower,
            range_upper=upper,
            protocol=self.protocol,
            chain=self.target_chain,
        )

    def _forced_intent(self, market: MarketSnapshot):
        if self.force_action == "open":
            pool_price = self._get_pool_price(market)
            weth_bal = market.balance(self.base_token)
            usdc_bal = market.balance(self.quote_token)
            deploy_weth = max(Decimal(str(weth_bal.balance)) - self.weth_reserve, Decimal("0"))
            deploy_usdc = max(Decimal(str(usdc_bal.balance)) - self.usdc_reserve, Decimal("0"))
            lower = pool_price * (Decimal("1") - self.range_half_width_pct)
            upper = pool_price * (Decimal("1") + self.range_half_width_pct)
            return Intent.lp_open(
                pool=self.pool,
                amount0=deploy_weth,
                amount1=deploy_usdc,
                range_lower=lower,
                range_upper=upper,
                protocol=self.protocol,
                chain=self.target_chain,
            )

        if self.force_action == "close":
            position_id = self.force_position_id or self._position_id
            if not position_id:
                return Intent.hold(reason="force close requested but no position id")
            return Intent.lp_close(
                position_id=str(position_id),
                pool=self.pool,
                collect_fees=True,
                protocol=self.protocol,
                chain=self.target_chain,
            )

        if self.force_action == "swap_weth_to_usdc":
            return Intent.swap(
                from_token=self.base_token,
                to_token=self.quote_token,
                amount_usd=self.force_swap_usd,
                max_slippage=self.swap_max_slippage,
                protocol=self.protocol,
                chain=self.target_chain,
            )

        if self.force_action == "swap_usdc_to_weth":
            return Intent.swap(
                from_token=self.quote_token,
                to_token=self.base_token,
                amount_usd=self.force_swap_usd,
                max_slippage=self.swap_max_slippage,
                protocol=self.protocol,
                chain=self.target_chain,
            )

        raise ValueError(f"Unknown force_action: {self.force_action}")

    def _get_pool_price(self, market: MarketSnapshot) -> Decimal:
        try:
            pool_data = market.pool_price_by_pair(
                self.base_token,
                self.quote_token,
                chain=self.target_chain,
                protocol=self.protocol,
                fee_tier=500,
            )
            price = Decimal(str(pool_data.price))
        except ValueError as exc:
            if "No pool reader registry configured" not in str(exc):
                raise
            price = Decimal(str(market.price(self.base_token, chain=self.target_chain)))

        if price <= 0:
            raise ValueError("Pool price is non-positive")
        return price

    def _price_in_active_range(self, pool_price: Decimal) -> bool:
        if self._active_lower is None or self._active_upper is None:
            return False
        return self._active_lower <= pool_price <= self._active_upper

    def _build_balancing_swap(self, weth_usd: Decimal, usdc_usd: Decimal):
        total = weth_usd + usdc_usd
        if total <= 0:
            return None

        imbalance_ratio = abs(weth_usd - usdc_usd) / total
        if imbalance_ratio <= self.rebalance_tolerance_pct:
            return None

        swap_usd = abs(weth_usd - usdc_usd) * self.swap_half_excess_fraction
        if swap_usd <= 0:
            return None

        if weth_usd > usdc_usd:
            return Intent.swap(
                from_token=self.base_token,
                to_token=self.quote_token,
                amount_usd=swap_usd,
                max_slippage=self.swap_max_slippage,
                protocol=self.protocol,
                chain=self.target_chain,
            )

        return Intent.swap(
            from_token=self.quote_token,
            to_token=self.base_token,
            amount_usd=swap_usd,
            max_slippage=self.swap_max_slippage,
            protocol=self.protocol,
            chain=self.target_chain,
        )

    def on_intent_executed(self, intent, success: bool, result):
        if not success:
            return

        intent_type = getattr(getattr(intent, "intent_type", None), "value", "")

        if intent_type == "LP_OPEN":
            position_id = getattr(result, "position_id", None)
            self._position_id = str(position_id) if position_id is not None else self._position_id
            self._active_lower = Decimal(str(getattr(intent, "range_lower", "0")))
            self._active_upper = Decimal(str(getattr(intent, "range_upper", "0")))
            self._pending_reopen = False

        if intent_type == "LP_CLOSE":
            self._position_id = None
            self._active_lower = None
            self._active_upper = None
            self._pending_reopen = True

    def get_persistent_state(self):
        return {
            "position_id": self._position_id,
            "active_lower": str(self._active_lower) if self._active_lower is not None else None,
            "active_upper": str(self._active_upper) if self._active_upper is not None else None,
            "pending_reopen": self._pending_reopen,
        }

    def load_persistent_state(self, state):
        if not state:
            return
        self._position_id = state.get("position_id")
        active_lower = state.get("active_lower")
        active_upper = state.get("active_upper")
        self._active_lower = Decimal(active_lower) if active_lower else None
        self._active_upper = Decimal(active_upper) if active_upper else None
        self._pending_reopen = bool(state.get("pending_reopen", False))

    def supports_teardown(self) -> bool:
        return True

    def get_open_positions(self):
        positions: list[PositionInfo] = []
        if self._position_id is not None:
            positions.append(
                PositionInfo(
                    position_type=PositionType.LP,
                    position_id=str(self._position_id),
                    chain=self.target_chain,
                    protocol=self.protocol,
                    value_usd=Decimal("0"),
                    details={
                        "pool": self.pool,
                        "range_lower": str(self._active_lower) if self._active_lower else None,
                        "range_upper": str(self._active_upper) if self._active_upper else None,
                    },
                )
            )

        return TeardownPositionSummary(
            deployment_id=getattr(self, "deployment_id", "base_clp_full"),
            timestamp=datetime.now(UTC),
            positions=positions,
        )

    def generate_teardown_intents(self, mode: TeardownMode | None = None, market: MarketSnapshot | None = None):
        if self._position_id is None:
            return []
        return [
            Intent.lp_close(
                position_id=str(self._position_id),
                pool=self.pool,
                collect_fees=True,
                protocol=self.protocol,
                chain=self.target_chain,
            )
        ]

    def get_status(self) -> dict[str, Any]:
        return {
            "strategy": "base_clp_full",
            "chain": self.target_chain,
            "pool": self.pool,
            "protocol": self.protocol,
            "position_id": self._position_id,
            "active_range": [str(self._active_lower), str(self._active_upper)]
            if self._active_lower is not None and self._active_upper is not None
            else None,
            "pending_reopen": self._pending_reopen,
        }
