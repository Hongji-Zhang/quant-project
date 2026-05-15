"""
A股真实交易成本模型

买入成本 = 佣金 + 过户费 + 滑点
卖出成本 = 佣金 + 印花税 + 过户费 + 滑点

佣金: 按成交金额 × commission_rate，最低 min_commission 元
印花税: 仅卖出，成交金额 × stamp_tax_rate
过户费: 成交金额 × transfer_fee_rate
滑点: 成交金额 × slippage_rate (可按市值分档覆盖)

向后兼容: 当 config 无 costs 节时，回退到单一 transaction_cost 费率。
"""
import numpy as np

LOT_SIZE = 100


class AShareCostModel:
    def __init__(self, config):
        costs_cfg = config.get("costs", {})
        self._has_costs = bool(costs_cfg)

        if self._has_costs:
            self.commission_rate = float(costs_cfg.get("commission_rate", 0.00025))
            self.min_commission = float(costs_cfg.get("min_commission", 5.0))
            self.stamp_tax_rate = float(costs_cfg.get("stamp_tax_rate", 0.0005))
            self.transfer_fee_rate = float(costs_cfg.get("transfer_fee_rate", 0.00001))
            self.slippage_rate = float(costs_cfg.get("slippage_rate", 0.0020))
        else:
            # 回退到旧单一费率
            params = config.get("parameters", {})
            legacy_cost = float(params.get("transaction_cost", 0.00051))
            self.commission_rate = legacy_cost
            self.min_commission = 0.0
            self.stamp_tax_rate = 0.0
            self.transfer_fee_rate = 0.0
            self.slippage_rate = 0.0

    @property
    def has_detailed_costs(self):
        return self._has_costs

    def buy_cost(self, trade_amount):
        """计算买入一笔的总成本。

        Args:
            trade_amount: float, 成交金额 (元)

        Returns:
            dict: {commission, transfer_fee, slippage, total}
                  stamp_tax 始终为 0 (买入不收印花税)
        """
        if trade_amount <= 0:
            return {"commission": 0.0, "transfer_fee": 0.0,
                    "slippage": 0.0, "stamp_tax": 0.0, "total": 0.0}

        commission = max(trade_amount * self.commission_rate, self.min_commission)
        transfer_fee = trade_amount * self.transfer_fee_rate
        slippage = trade_amount * self.slippage_rate
        total = commission + transfer_fee + slippage

        return {
            "commission": round(commission, 2),
            "transfer_fee": round(transfer_fee, 2),
            "slippage": round(slippage, 2),
            "stamp_tax": 0.0,
            "total": round(total, 2),
        }

    def sell_cost(self, trade_amount):
        """计算卖出一笔的总成本。

        Args:
            trade_amount: float, 成交金额 (元)

        Returns:
            dict: {commission, stamp_tax, transfer_fee, slippage, total}
        """
        if trade_amount <= 0:
            return {"commission": 0.0, "stamp_tax": 0.0,
                    "transfer_fee": 0.0, "slippage": 0.0, "total": 0.0}

        commission = max(trade_amount * self.commission_rate, self.min_commission)
        stamp_tax = trade_amount * self.stamp_tax_rate
        transfer_fee = trade_amount * self.transfer_fee_rate
        slippage = trade_amount * self.slippage_rate
        total = commission + stamp_tax + transfer_fee + slippage

        return {
            "commission": round(commission, 2),
            "stamp_tax": round(stamp_tax, 2),
            "transfer_fee": round(transfer_fee, 2),
            "slippage": round(slippage, 2),
            "total": round(total, 2),
        }

    def trade_cost(self, side, trade_amount):
        """便捷方法：根据方向计算交易成本。

        Args:
            side: 'buy' | 'sell'
            trade_amount: float, 成交金额 (元)

        Returns:
            dict: cost breakdown
        """
        if side == 'buy':
            return self.buy_cost(trade_amount)
        else:
            return self.sell_cost(trade_amount)

    @staticmethod
    def round_lots(shares):
        """向下取整到 LOT_SIZE 的整数倍。"""
        return int(shares // LOT_SIZE) * LOT_SIZE

    @staticmethod
    def round_lots_up(shares):
        """向上取整到 LOT_SIZE 的整数倍。"""
        return int((shares + LOT_SIZE - 1) // LOT_SIZE) * LOT_SIZE
