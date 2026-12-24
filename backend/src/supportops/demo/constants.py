"""Names the seeder writes and demo login looks up, in one place so they can't drift apart."""

from datetime import timedelta

VELOURA_SLUG = "veloura"
# Owns the sample orders that every demo customer gets a copy of.
SAMPLE_CUSTOMER_EMAIL = "sample.customer@veloura.example"
DEMO_ADMIN_EMAIL = "demo.admin@veloura.example"
# Key in tenants.settings with the ISO time of the last seed; copied dates are shifted from it.
SEEDED_AT = "seeded_at"
# Keys in tenants.settings the chat reads (spec 04, R44). Never secrets: any request can read them.
STARTER_QUESTIONS = "starter_questions"
SUPPORT_CONTACT = "support_contact"

DEMO_LIFETIME = timedelta(hours=24)
CAP_WINDOW = timedelta(hours=1)
