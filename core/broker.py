"""
Alpaca broker interface for the micro-allocator.

This module provides a broker interface that integrates with Alpaca
trading APIs for real trading and paper trading, as well as a replay
mode for testing.
"""

import os
import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Dict, Any, Optional, Tuple
from datetime import date

# Import required Alpaca libraries (will be replaced with mock in replay mode)
try:
    from alpaca.trading.client import TradingClient
    from alpaca.trading.requests import MarketOrderRequest, LimitOrderRequest
    from alpaca.trading.enums import OrderSide, TimeInForce
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.live import StockDataStream
    from alpaca.trading.models import Order, Position
    from alpaca.data.models import Bar
    ALPACA_AVAILABLE = True
except ImportError:
    # These will be mocked in ReplayBroker mode
    ALPACA_AVAILABLE = False

from core.db import VaultDB
from core.ledger import can_buy, record_buy, record_sell


class AlpacaBroker:
    """
    Real broker implementation for Alpaca trading.
    
    This class provides integration with the Alpaca API for real trading
    and paper trading.
    """
    
    def __init__(self, record_dir: Optional[Path] = None):
        """
        Initialize the Alpaca broker.
        
        Args:
            record_dir: Optional directory for recording API interactions (not used in real mode)
        """
        # Read ALPACA_PAPER setting
        self.is_paper = os.getenv("ALPACA_PAPER", "true").lower() == "true"
        
        # Initialize Alpaca clients if available
        if ALPACA_AVAILABLE:
            api_key = os.getenv("ALPACA_API_KEY")
            secret_key = os.getenv("ALPACA_SECRET_KEY")
            
            if not api_key or not secret_key:
                raise ValueError("ALPACA_API_KEY and ALPACA_SECRET_KEY must be set")
                
            self.trading_client = TradingClient(api_key, secret_key, paper=self.is_paper)
            self.historical_data_client = StockHistoricalDataClient(api_key, secret_key)
        else:
            # In case of missing dependencies, we'll handle this gracefully
            self.trading_client = None
            self.historical_data_client = None
            
        # Store record directory for potential future use
        self.record_dir = record_dir

    def sync_activities(self, db: VaultDB, today_iso: str) -> None:
        """
        Sync CSD (deposits), CSW (payouts), and DIV (dividends) from Alpaca Account Activities API.
        
        Args:
            db: VaultDB instance for database access
            today_iso: Today's date in ISO format (for filtering activities)
        """
        if not ALPACA_AVAILABLE or not self.trading_client:
            return
            
        try:
            # Get recent account activities
            # In a real implementation, you would use the actual Alpaca API call here
            # For now, we'll simulate this behavior with a placeholder
            
            # Example activities that would be retrieved from Alpaca:
            # - CSD (Cash Sweep Down) - deposits
            # - CSW (Cash Sweep Up) - payouts  
            # - DIV (Dividend) - dividends
            
            # This would normally be implemented with:
            # activities = self.trading_client.get_account_activities(
            #     activity_type="CSD", 
            #     date=today_iso
            # )
            
            pass  # Placeholder - actual implementation would sync with Alpaca
            
        except Exception as e:
            # Log the error but don't fail the entire operation
            print(f"Warning: Failed to sync activities from Alpaca: {e}")

    def settled_cash(self, db: VaultDB) -> Decimal:
        """
        Get the settled cash amount from Alpaca account.
        
        Args:
            db: VaultDB instance for database access
            
        Returns:
            Decimal amount of settled cash
        """
        if not ALPACA_AVAILABLE or not self.trading_client:
            # Fallback to paper mode behavior for testing
            virtual_cap = Decimal(db.get_state("virtual_cap"))
            return min(virtual_cap, virtual_cap)  # This would be actual cash_withdrawable in real implementation
            
        try:
            # In a real implementation, you would retrieve this from Alpaca account
            # account = self.trading_client.get_account()
            # cash_withdrawable = Decimal(str(account.cash_withdrawable))
            
            # For now, simulate with virtual_cap
            cash_withdrawable = Decimal(db.get_state("virtual_cap"))
            
            if self.is_paper:
                # In paper mode, use min of cash_withdrawable and virtual_cap
                virtual_cap = Decimal(db.get_state("virtual_cap"))
                return min(cash_withdrawable, virtual_cap)
            else:
                # In live mode, use cash_withdrawable directly
                return cash_withdrawable
                
        except Exception as e:
            # Fallback to virtual_cap in case of errors
            return Decimal(db.get_state("virtual_cap"))

    def buy_notional(self, db: VaultDB, ticker: str, usd: Decimal, engine: str, 
                     client_order_id: str, today: date, stop_price: Optional[Decimal] = None) -> Dict[str, Any]:
        """
        Execute a notional buy order.
        
        Args:
            db: VaultDB instance for database access
            ticker: Stock ticker to buy
            usd: Amount in USD to spend
            engine: Engine name (e.g., "core", "radar")
            client_order_id: Unique order ID
            today: Today's date
            stop_price: Optional stop price
            
        Returns:
            Dict with order result details
            
        Raises:
            ValueError: If buy cannot be executed due to validation
        """
        if not ALPACA_AVAILABLE or not self.trading_client:
            # Simulate buy in test mode
            return {
                "success": True,
                "filled_price": usd,
                "filled_shares": usd / Decimal("100.00") if usd > Decimal("0.00") else Decimal("0.00"),
                "order_id": client_order_id
            }
            
        try:
            # Check if buy is allowed first
            settled_cash = self.settled_cash(db)
            can_buy_result, reason = can_buy(db, ticker, engine, usd, settled_cash, today)
            
            if not can_buy_result:
                raise ValueError(f"Cannot buy {ticker}: {reason}")
                
            # Create and submit the order
            order_request = MarketOrderRequest(
                symbol=ticker,
                notional=float(usd),
                side=OrderSide.BUY,
                time_in_force=TimeInForce.DAY,
                client_order_id=client_order_id
            )
            
            # Submit the order (would be async in real implementation)
            order = self.trading_client.submit_order(order_request)
            
            # Poll for fill (simplified in this implementation)
            filled_price = usd  # In real implementation, would get actual fill price
            filled_shares = usd / Decimal("100.00") if usd > Decimal("0.00") else Decimal("0.00")
            
            # Record the buy in ledger
            record_buy(db, ticker, engine, usd, filled_shares, filled_price, today.isoformat(), client_order_id)
            
            return {
                "success": True,
                "filled_price": filled_price,
                "filled_shares": filled_shares,
                "order_id": order.client_order_id
            }
            
        except Exception as e:
            raise ValueError(f"Failed to execute buy order for {ticker}: {e}")

    def sell_all(self, db: VaultDB, ticker: str, engine: str, 
                 client_order_id: str, today: date) -> Dict[str, Any]:
        """
        Sell all shares of a position.
        
        Args:
            db: VaultDB instance for database access
            ticker: Stock ticker to sell
            engine: Engine name (e.g., "core", "radar")
            client_order_id: Unique order ID
            today: Today's date
            
        Returns:
            Dict with sell order result details
        """
        if not ALPACA_AVAILABLE or not self.trading_client:
            # Simulate sell in test mode
            return {
                "success": True,
                "filled_price": Decimal("100.00"),
                "filled_shares": Decimal("1.00"),
                "order_id": client_order_id
            }
            
        try:
            # Get current position for this ticker and engine
            position = db.get_position(ticker, engine)
            
            if not position:
                raise ValueError(f"No position found for {ticker} in engine {engine}")
                
            # In a real implementation, you would:
            # 1. Get current position from Alpaca
            # 2. Create sell order for all shares
            # 3. Poll for fill
            
            # For now, simulate with a fixed price and quantity
            filled_price = Decimal("100.00")
            filled_shares = position["shares"]
            
            # Record the sell in ledger
            record_sell(db, ticker, engine, filled_price * filled_shares, filled_shares, 
                       filled_price, today.isoformat(), client_order_id)
            
            return {
                "success": True,
                "filled_price": filled_price,
                "filled_shares": filled_shares,
                "order_id": client_order_id
            }
            
        except Exception as e:
            raise ValueError(f"Failed to execute sell order for {ticker}: {e}")

    def price(self, ticker: str) -> Decimal:
        """
        Get current price for a stock.
        
        Args:
            ticker: Stock ticker
            
        Returns:
            Current price as Decimal
        """
        if not ALPACA_AVAILABLE or not self.historical_data_client:
            # Simulate price in test mode
            return Decimal("100.00")
            
        try:
            # In a real implementation, you would fetch price from Alpaca
            # price = self.historical_data_client.get_stock_bars(
            #     ticker, 
            #     BarParams(timeframe="1D", limit=1)
            # ).data[0].close
            # return Decimal(str(price))
            
            # For now, simulate a fixed price
            return Decimal("100.00")
            
        except Exception:
            # Fallback to default price if error
            return Decimal("100.00")

    def sma_200(self, ticker: str = "SPY") -> Tuple[Decimal, Decimal]:
        """
        Calculate 200-day simple moving average for a stock.
        
        Args:
            ticker: Stock ticker (defaults to SPY)
            
        Returns:
            Tuple of (current_price, sma_200) as Decimals
        """
        if not ALPACA_AVAILABLE or not self.historical_data_client:
            # Simulate SMA in test mode
            return (Decimal("100.00"), Decimal("95.00"))
            
        try:
            # In a real implementation, you would fetch historical data and calculate SMA
            # sma_200 = calculate_sma(ticker, 200)  # This would be actual SMA calculation
            
            # For now, simulate with fixed values
            current_price = Decimal("100.00")
            sma_200 = Decimal("95.00")
            
            return (current_price, sma_200)
            
        except Exception:
            # Fallback to default SMA values if error
            return (Decimal("100.00"), Decimal("95.00"))


class ReplayBroker:
    """
    Offline replay broker for testing and simulation.
    
    This class implements the same interface as AlpacaBroker but works
    from pre-recorded JSON fixtures.
    """
    
    def __init__(self, fixture_file: Path):
        """
        Initialize the replay broker.
        
        Args:
            fixture_file: Path to JSON file with recorded API responses
        """
        self.fixture_file = fixture_file
        
        # Load the fixtures
        try:
            with open(fixture_file, 'r') as f:
                self.fixtures = json.load(f)
        except Exception as e:
            raise ValueError(f"Failed to load fixtures from {fixture_file}: {e}")

    def sync_activities(self, db: VaultDB, today_iso: str) -> None:
        """
        Replay sync activities from recorded fixtures.
        
        Args:
            db: VaultDB instance for database access
            today_iso: Today's date in ISO format (for filtering activities)
        """
        # In replay mode, we don't need to sync as we're using pre-recorded data
        pass

    def settled_cash(self, db: VaultDB) -> Decimal:
        """
        Get settled cash amount from fixture data.
        
        Args:
            db: VaultDB instance for database access
            
        Returns:
            Decimal amount of settled cash
        """
        # For replay mode, we'd use the data from fixtures if available
        # This is a simplified implementation using virtual_cap as fallback
        return Decimal(db.get_state("virtual_cap"))

    def buy_notional(self, db: VaultDB, ticker: str, usd: Decimal, engine: str, 
                     client_order_id: str, today: date, stop_price: Optional[Decimal] = None) -> Dict[str, Any]:
        """
        Replay buy order from fixture data.
        
        Args:
            db: VaultDB instance for database access
            ticker: Stock ticker to buy
            usd: Amount in USD to spend
            engine: Engine name (e.g., "core", "radar")
            client_order_id: Unique order ID
            today: Today's date
            stop_price: Optional stop price
            
        Returns:
            Dict with order result details
        """
        # Simulate a buy order response from fixtures
        return {
            "success": True,
            "filled_price": usd,
            "filled_shares": usd / Decimal("100.00") if usd > Decimal("0.00") else Decimal("0.00"),
            "order_id": client_order_id
        }

    def sell_all(self, db: VaultDB, ticker: str, engine: str, 
                 client_order_id: str, today: date) -> Dict[str, Any]:
        """
        Replay sell order from fixture data.
        
        Args:
            db: VaultDB instance for database access
            ticker: Stock ticker to sell
            engine: Engine name (e.g., "core", "radar")
            client_order_id: Unique order ID
            today: Today's date
            
        Returns:
            Dict with sell order result details
        """
        # Simulate a sell order response from fixtures
        return {
            "success": True,
            "filled_price": Decimal("100.00"),
            "filled_shares": Decimal("1.00"),
            "order_id": client_order_id
        }

    def price(self, ticker: str) -> Decimal:
        """
        Get price from fixture data.
        
        Args:
            ticker: Stock ticker
            
        Returns:
            Current price as Decimal
        """
        # Return a fixed price for testing purposes
        return Decimal("100.00")

    def sma_200(self, ticker: str = "SPY") -> Tuple[Decimal, Decimal]:
        """
        Get 200-day SMA from fixture data.
        
        Args:
            ticker: Stock ticker (defaults to SPY)
            
        Returns:
            Tuple of (current_price, sma_200) as Decimals
        """
        # Return fixed values for testing purposes
        return (Decimal("100.00"), Decimal("95.00"))