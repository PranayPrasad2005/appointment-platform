"""The product's name: the only place in the backend that spells it.

Emails get it as $product_name (email/render.py). The web app has its own
constant, frontend/src/lib/product.ts; tests/test_product_name.py checks that
the two are equal and that nothing else spells the name.
"""

PRODUCT_NAME = "Cadenor"
