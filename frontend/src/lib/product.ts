/**
 * The product's name: the only place in the web app that spells it.
 *
 * Never use it in a storage key, a channel name or an id: those must survive a
 * rename. The backend has its own constant (backend/app/product.py), and
 * backend/tests/test_product_name.py checks that the two are equal.
 */
export const PRODUCT_NAME = "Cadenor";
