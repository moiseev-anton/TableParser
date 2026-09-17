"""Compatibility entry point; implementation lives in tools.audits."""
from tools.audits.backtest_confirmation_reuse import active, propose, truth, run, main

if __name__ == '__main__':
    main()
