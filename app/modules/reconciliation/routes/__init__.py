"""HTTP routes of Reconciliation: upload a settlement file, reconcile it, read
its report. Admins only.

reconciliation_routes.router is included by app/main.py. dependencies.py
holds the pieces the routes take from outside (today's date, the CSV body),
so tests can replace them.
"""
