from types import SimpleNamespace

from gazar.broker_verification import verify_demo_account


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_REAL = 1

    def __init__(self, *, trade_mode=0, company="Exness Technologies Ltd",
                 server="Exness-MT5Trial10", leverage=500,
                 trade_allowed=True, trade_expert=True,
                 connected=True, balance=1000.0, equity=1000.0,
                 free_margin=1000.0, margin_level=0.0):
        self.trade_mode = trade_mode
        self.company = company
        self.server = server
        self.leverage = leverage
        self.trade_allowed = trade_allowed
        self.trade_expert = trade_expert
        self.connected = connected
        self.balance = balance
        self.equity = equity
        self.free_margin = free_margin
        self.margin_level = margin_level

    def terminal_info(self):
        return SimpleNamespace(connected=self.connected, build=6304,
                               version=(500, 6304, "test"))

    def account_info(self):
        return SimpleNamespace(
            login=123456789,
            trade_mode=self.trade_mode,
            company=self.company,
            server=self.server,
            currency="USD",
            leverage=self.leverage,
            balance=self.balance,
            equity=self.equity,
            margin_free=self.free_margin,
            margin_level=self.margin_level,
            trade_allowed=self.trade_allowed,
            trade_expert=self.trade_expert,
        )


def test_verified_exness_demo_account():
    result = verify_demo_account(FakeMT5())
    assert result.verified is True
    assert result.status == "VERIFIED_DEMO"
    assert result.is_demo is True
    assert result.company == "Exness Technologies Ltd"
    assert result.server == "Exness-MT5Trial10"
    assert result.leverage == 500
    assert result.login_masked == "*******89"
    assert result.blockers == ()


def test_live_account_is_rejected_fail_closed():
    result = verify_demo_account(
        FakeMT5(trade_mode=FakeMT5.ACCOUNT_TRADE_MODE_REAL)
    )
    assert result.verified is False
    assert "ACCOUNT_IS_NOT_DEMO" in result.blockers


def test_wrong_broker_company_is_rejected():
    result = verify_demo_account(FakeMT5(company="Other Broker Ltd"))
    assert result.verified is False
    assert "BROKER_COMPANY_DOES_NOT_MATCH_EXNESS" in result.blockers


def test_disabled_trading_permissions_block_verification():
    result = verify_demo_account(
        FakeMT5(trade_allowed=False, trade_expert=False)
    )
    assert result.verified is False
    assert "ACCOUNT_TRADING_NOT_ALLOWED" in result.blockers
    assert "ACCOUNT_EXPERT_TRADING_NOT_ALLOWED" in result.blockers


def test_simulated_account_is_never_reported_as_verified_demo():
    result = verify_demo_account(FakeMT5(), simulated=True)
    assert result.status == "SIMULATED"
    assert result.verified is False
    assert "SIMULATED_BROKER_NOT_REAL_DEMO_VERIFIED" in result.blockers


def test_missing_account_information_blocks_verification():
    class MissingAccount(FakeMT5):
        def account_info(self):
            return None

    result = verify_demo_account(MissingAccount())
    assert result.verified is False
    assert "MT5_ACCOUNT_INFO_UNAVAILABLE" in result.blockers
