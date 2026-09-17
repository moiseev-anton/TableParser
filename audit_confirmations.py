"""Compatibility entry point; implementation lives in tools.audits."""
from tools.audits.audit_confirmations import FIELDS, CONTEXT, encoded, business, summarize, audit, main

if __name__ == '__main__':
    main()
