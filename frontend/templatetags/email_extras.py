from django import template

register = template.Library()

INTENT_MAP = {
    "sales_inquiry": "Offer",
    "bug_report": "Report",
    "support_ticket": "Support",
    "meeting_request": "Request",
    "meeting_requeest": "Request",  # Handles typo variant if present in DB
    "spam": "Spam",
}

@register.filter(name="clean_intent")
def clean_intent(value):
    if not value:
        return "Pending"
    key = str(value).strip().lower()
    return INTENT_MAP.get(key, str(value).replace("_", " ").title())