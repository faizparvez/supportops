"""All reads and writes of tenant data made by the API.

Every function takes the tenant ID and filters by it, even though RLS does too: either layer
alone must be enough (ADR-0013). Functions never commit; the caller owns the transaction.
"""
