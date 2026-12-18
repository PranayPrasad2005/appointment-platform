/**
 * Every query key starts with the business it belongs to:
 *     tenantKey(me.tenant.id, "booking-settings")
 * The whole cache is also cleared on every login, business switch and logout
 * (session/controller.ts); the prefix is a second guard, so a key can never
 * match another business's data even within one session.
 */
export function tenantKey(tenantId: string, ...parts: (string | number | Record<string, unknown>)[]) {
  return ["tenant", tenantId, ...parts] as const;
}
