"""HTTP routes of Payment Processing: bill inquiry, pay a bill, read one payment.

payment_routes.router is included by app/main.py. dependencies.py holds the
pieces the routes take from outside (sessions, biller adapters, fraud check,
notifications, today's date), so tests can replace each one.
"""
