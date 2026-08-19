"""
Product knowledge base for the POC — hardcoded for one product to start.
Swap for a DB-backed table once you're past the POC.
"""

PRODUCTS = {
    "acme_widget": {
        "display_name": "Acme Widget Pro",
        # keyword_spotter matches these against the live transcript (case-insensitive, word-boundary)
        "keywords": [
            "warranty", "battery life", "waterproof", "wireless",
            "money-back guarantee", "free shipping", "discount", "bundle",
        ],
        # fed to the LLM accuracy check as ground truth to judge claims against
        "facts": [
            "Battery lasts up to 18 hours on a single charge.",
            "IP67 waterproof rating, not fully submersible.",
            "12-month warranty, extendable to 24 months.",
            "Ships in 3-5 business days domestically.",
        ],
    }
}


def get_product(product_id: str) -> dict:
    if product_id not in PRODUCTS:
        raise KeyError(f"Unknown product_id: {product_id}")
    return PRODUCTS[product_id]
