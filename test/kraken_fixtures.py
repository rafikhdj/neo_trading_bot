"""Read-only HTTP fixtures preserved independently of the retired live engine."""

from decimal import Decimal as D
from unittest.mock import Mock


def response(result=None, errors=None, status=200):
    return Mock(
        status_code=status,
        json=Mock(return_value={"error": errors or [], "result": result or {}}),
    )


def row(status="closed", executed=".0001"):
    return {
        "descr": {
            "pair": "XBTEUR",
            "type": "buy",
            "ordertype": "limit",
            "price": "50100",
            "leverage": "none",
        },
        "cl_ord_id": "client-1",
        "vol": ".0001",
        "vol_exec": executed,
        "cost": "5" if D(executed) else "0",
        "fee": ".02" if D(executed) else "0",
        "status": status,
        "trades": ["trade-1"] if D(executed) else [],
    }
